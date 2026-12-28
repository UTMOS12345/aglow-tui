#!/usr/bin/env python3
"""Try Aglow with made-up data:  uv run demo.py

Builds a temporary home folder with invented notes and plans, and starts the dashboard inside it.
Your own files are not read or changed. The folder is deleted when you quit.
"""
import json
import os
import runpy
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

SYSTEM = Path(__file__).resolve().parent / "system"


def build(home, today=None):
    """Write the invented vault and plan files under home/aglow-notes."""
    today = today or date.today()

    def day(n):
        return (today + timedelta(days=n)).strftime("%b %d")

    def write(path, text):
        p = home / "aglow-notes" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    for folder in ("00_Inbox", "01_Daily", "02_Areas", "03_Knowledge", "04_Sources", "05_Reviews", "99_System"):
        (home / "aglow-notes/vault" / folder).mkdir(parents=True, exist_ok=True)

    write("plans/Timeline.md", "# Timeline\n\n## Master Deadline List\n\n| Date | Type | Milestone | Tier |\n|---|---|---|---|\n"
          f"| {day(3)} | club | Robot arm: first test | B |\n"
          f"| {day(9)} | school | History essay draft | B |\n"
          f"| {day(20)} | contest | Bridge design contest closes | A |\n"
          f"| {day(45)} | fair | ⭐ Science fair | S |\n")
    main = ["Read about shift registers", "Write the counter and its test", "Fix the failing test", "Add the UART sender",
            "Test the UART sender", "Rest", "Write the README"]
    write("plans/Main plan.md", "# Main plan\n\n## Day-by-day schedule\n\n| Date | h | Do | Check |\n|---|---|---|---|\n"
          + "".join(f"| {day(i)} | 2 | {t} | It works and I can explain it |\n" for i, t in enumerate(main)))
    skills = ["Solder ten joints", "Measure ten resistors", "Draw the base plate in CAD", "Print the base plate",
              "Read a data sheet", "Off", "Tidy the workbench"]
    write("plans/Skills plan.md", "# Skills plan\n\n## Skills block, day by day\n\n| Date | Do | Skill | Project |\n|---|---|---|---|\n"
          + "".join(f"| {day(i)} | {t} | bench | Robot arm |\n" for i, t in enumerate(skills)))
    write("plans/Projects.md", "# Projects\n\n| Project | Stage | Next action | Blocked | Expected |\n|---|---|---|---|---|\n"
          "| Robot arm | Build | Mount the second servo | | |\n| Weather station | Design | Choose a humidity sensor | | |\n"
          "| Bridge model | Test | Load it with 5 kg | | |\n")
    write("plans/school/plan.json", json.dumps({
        "grades": [{"subject": s, "percent": p, "grade": g, "coverage": c, "next": [{"grade": g + 1, "needed": n}]}
                   for s, p, g, c, n in [("Physics", 78, 6, 40, 86), ("Mathematics", 71, 5, 35, 76),
                                         ("History", 64, 5, 50, 74), ("Computer Science", 82, 6, 30, 88)]],
        "tasks": [{"subject": "Physics", "title": "Pendulum report", "due_at": (today + timedelta(days=4)).isoformat(),
                   "open": True, "category": "Summative", "task_type": "Lab", "weight": 20},
                  {"subject": "History", "title": "Essay draft", "due_at": (today + timedelta(days=9)).isoformat(),
                   "open": True, "category": "Summative", "task_type": "Essay", "weight": 25}]}))
    write("plans/school/tasks.json", json.dumps({"generated_at": f"{today.isoformat()}T07:00:00"}))

    write(f"vault/00_Inbox/{today.isoformat()}.md", f"---\ntags: [inbox]\n---\n# Inbox {today.isoformat()}\n\n"
          "- [ ] 08:10 Ask about a bigger servo\n- [ ] 09:25 Idea: log the room temperature every minute\n")
    notes = {
        "Shift register": "A shift register is a chain of flip-flops. On every clock edge each bit moves one place.\n"
                          "It turns parallel data into serial data, which is how a [[UART]] sends a byte.",
        "UART": "UART sends one bit at a time without a shared clock. Both sides must agree on the baud rate.\n"
                "A frame is a start bit, eight data bits and a stop bit. See [[Shift register]].",
        "Pendulum": "For small swings the period is T = 2π√(L/g). It does not depend on the mass.\n"
                    "Plot T² against L: the slope is 4π²/g.",
        "Photosynthesis": "Plants use light to make glucose from carbon dioxide and water.\n"
                          "The light reactions happen in the thylakoids and the Calvin cycle in the stroma.",
        "Torque": "Torque is force times the distance from the axis. A servo's stall torque limits what an arm can lift.",
    }
    for title, body in notes.items():
        write(f"vault/03_Knowledge/{title}.md", f"---\ntags: [demo]\n---\n# {title}\n\n{body}\n")

    # two plugins: the school screen, and a second folder of notes that needs no code
    write("telescope/Mirror.md", "# Mirror\n\nA parabolic mirror brings parallel light to one point: the focus.\n")
    settings = home / ".config/aglow-tui"
    (settings / "plugins/telescope").mkdir(parents=True, exist_ok=True)
    (settings / "config.toml").write_text('[home]\ngoal = "Science fair"\n\n[plugins]\non = ["ib", "telescope"]\n', encoding="utf-8")
    (settings / "plugins/telescope/plugin.toml").write_text(
        'title = "Telescope"\nabout = "notes of the astronomy club"\napi = 1\n\n[vault]\nfolder = "~/aglow-notes/telescope"\n', encoding="utf-8")
    (home / "tui.json").write_text(json.dumps({"dashboard": {"split": "columns", "groups": [
        {"size": 4, "panels": [{"name": "schedule", "size": 4}, {"name": "maker", "size": 4}]},
        {"size": 4, "panels": [{"name": "countdown", "size": 4}, {"name": "ib", "size": 4}]}]}}), encoding="utf-8")
    return home


def main():
    with tempfile.TemporaryDirectory(prefix="aglow-demo-") as tmp:
        home = build(Path(tmp))
        os.environ["HOME"] = str(home)          # every path in Aglow starts at the home folder
        for name in ("AGLOW_HOME", "AGLOW_CONFIG", "AGLOW_STATE", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            os.environ.pop(name, None)          # nothing may point to your real files
        os.environ["AGLOW_TUI_CONFIG"] = str(home / "tui.json")
        os.chdir(home)
        sys.path.insert(0, str(SYSTEM))
        sys.argv = [str(SYSTEM / "tui.py")]
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
