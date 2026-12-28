#!/usr/bin/env python3
"""Try Aglow with made-up data:  uv run demo.py
Or one of its types:             uv run demo.py student      (minimal, student, ib, maker, full)

Builds a temporary home folder with invented notes and plans, and starts the dashboard inside it.
Your own files are not read or changed. The folder is deleted when you quit.
"""
import json
import os
import runpy
import shutil
import subprocess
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
    (settings / "config.toml").write_text('[home]\ngoal = "Science fair"\n\n[plugins]\non = ' + json.dumps(["ib", *(["convert"] if sys.platform != "darwin" else []), "telescope"]) + "\n", encoding="utf-8")
    (settings / "plugins/telescope/plugin.toml").write_text(
        'title = "Telescope"\nabout = "notes of the astronomy club"\napi = 1\n\n[vault]\nfolder = "~/aglow-notes/telescope"\n', encoding="utf-8")
    (home / "tui.json").write_text(json.dumps({"dashboard": {"split": "columns", "groups": [
        {"size": 4, "panels": [{"name": "schedule", "size": 4}, {"name": "maker", "size": 4}]},
        {"size": 4, "panels": [{"name": "countdown", "size": 4}, {"name": "ib", "size": 4}]}]}}), encoding="utf-8")
    return home


CARDS = [
    ("Physics", "Why do you time ten swings of a pendulum and not one?", "My reaction time is the same, but now it is spread over ten swings.", [(-19, 3), (-17, 3), (-10, 3)]),
    ("Physics", "The bob gets twice as heavy. What happens to the period, and why?", "Nothing. The force doubles and the mass doubles, so the acceleration stays the same.", [(-15, 2), (-13, 1), (-12, 3), (-7, 3)]),
    ("Electronics", "Why does a shift register need a clock?", "All bits must move at the same moment, or one bit could run through several places at once.", [(-14, 3), (-11, 3), (-3, 4)]),
    ("Electronics", "What must both sides of a UART know before the first byte?", "The baud rate. There is no clock wire, so the receiver counts the time itself.", [(-9, 3), (-7, 3), (-1, 3)]),
    ("Electronics", "Why can a servo hold more weight close to its axis?", "The torque is force times distance: half the distance, twice the force.", [(-4, 2), (-2, 3)]),
    ("History", "Why did canals lose against railways so quickly?", "Trains were faster, ran in winter and could go uphill without locks.", [(-5, 3), (-3, 2)]),
    ("Physics", "Why is the graph of T² against L a straight line, but T against L is not?", "", []),
]
WORK = [  # (days ago, block, area, from, until, result, did, next)
    (5, "Main", "Main", "08:05", "10:50", "done", "Read about shift registers, drew one with four flip-flops", ""),
    (5, "Skills", "Engineering", "12:10", "13:55", "done", "Ten solder joints, eight are good", ""),
    (4, "Main", "Main", "08:00", "10:40", "part", "The counter works, its test does not", "Look at the reset line first"),
    (4, "Study", "Physics", "19:30", "20:20", "done", "Pendulum: measured T for five lengths", ""),
    (3, "Main", "Main", "08:15", "11:00", "done", "Found it: the reset was active low", ""),
    (3, "Skills", "Engineering", "12:00", "14:00", "done", "Base plate drawn", ""),
    (2, "Main", "Main", "09:00", "10:30", "part", "Half of the UART sender", "The stop bit"),
    (1, "Main", "Main", "08:00", "11:05", "done", "UART sender sends a whole byte", ""),
    (1, "Skills", "Engineering", "12:05", "13:50", "done", "Base plate printed, one hole is too small", "Drill it to 4 mm"),
    (0, "Main", "Main", "08:05", "10:55", "done", "Read the data sheet, chose a baud rate of 9600", "Write the test for the sender"),
]


def fill(today=None):
    """Cards with a history and a work log. It uses the program's own functions, so HOME must already be the demo."""
    import memory
    import work
    today = today or date.today()
    cfg = memory.aglow.load_config()
    for topic, question, answer, reviews in CARDS:
        card = memory.add(cfg, topic, question, answer)
        for ago, grade in reviews:
            memory.write_log(cfg, {"id": card.id, "day": (today + timedelta(days=ago)).isoformat(), "g": grade, "s": 25})
    memory.add(cfg, "Physics", "PR 3 – Block on a moving wedge", kind="problem")
    for ago, label, area, start, end, result, did, after in WORK:
        d = today - timedelta(days=ago)
        at = {k: f"{d.isoformat()}T{v}:00" for k, v in (("at", start), ("until", end))}
        plan = {"Main": ["08:00", "11:00"], "Skills": ["12:00", "14:00"], "Study": ["19:30", "20:15"]}[label]
        work.write(cfg, d, do="finish", of="", label=label, k=1, area=area, plan=plan, result=result, did=did, stuck="", next=after, **at)
    work.must(cfg, today, "Send one byte over the wire")

    # a draft of the note converter: the local model really made it from the rough text beside it
    import place
    draft = SYSTEM.parent / "docs/demo-draft"
    job = json.loads((draft / "job.json").read_text(encoding="utf-8"))
    jobs, staging = place.STATE / "convert/jobs" / job["id"], cfg["paths"]["vault"] / "00_Inbox/converted" / job["id"]
    for folder, files in ((jobs, ["job.json"]), (jobs / "src", ["pendulum lab.txt"]), (staging, [job["notes"][0]["file"]])):
        folder.mkdir(parents=True, exist_ok=True)
        for name in files:
            shutil.copy(draft / name, folder / name)


def own_model():
    """Your local model, if there is one: then the chat works in the demo, too. Asked before the demo is the home folder."""
    r = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", f"import sys; sys.path.insert(0, {str(SYSTEM)!r}); import qwen; print(qwen.MODEL)"], capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip()


def enter(home, model="", kind=""):
    """Make the demo the home folder of this program. kind: a ready-made type, like "student"."""
    if model and Path(model).exists():
        with open(home / ".config/aglow-tui/config.toml", "a", encoding="utf-8") as f:
            f.write(f"\n[qwen]\nmodel = {json.dumps(model)}\n")
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)      # every path in Aglow starts at the home folder (Windows: the second name)
    for name in ("AGLOW_HOME", "AGLOW_CONFIG", "AGLOW_STATE", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        os.environ.pop(name, None)              # nothing may point to your real files
    os.environ["AGLOW_TUI_CONFIG"] = str(home / "tui.json")
    os.chdir(home)
    if kind:                                    # a program of its own: this one has not read the settings yet
        conf = home / ".config/aglow-tui/config.toml"
        conf.write_text(conf.read_text(encoding="utf-8").replace('"ib", ', "").replace('"convert", ', ""), encoding="utf-8")
        r = subprocess.run([sys.executable, "-X", "utf8", "-I", str(SYSTEM / "profiles.py"), "use", kind], capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            sys.exit(r.stderr.strip())
    sys.path.insert(0, str(SYSTEM))
    fill()


def main(kind=""):
    with tempfile.TemporaryDirectory(prefix="aglow-demo-", ignore_cleanup_errors=True) as tmp:
        try:
            enter(build(Path(tmp).resolve()), own_model(), kind)
            sys.argv = [str(SYSTEM / "tui.py")]
            runpy.run_path(sys.argv[0], run_name="__main__")
        finally:
            os.chdir(SYSTEM)                    # Windows does not delete the folder a program stands in


if __name__ == "__main__":
    main(*sys.argv[1:2])
