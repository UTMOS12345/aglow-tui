"""A small second brain in a temp folder, for the tests of the agent (no real files, no network, no model)."""

import json
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import aglow
import control
import embed
import memory
import night
import qwen
import recall

TODAY = date.today()


class World:
    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.vault = self.root / "vault"
        self.write("03_Knowledge/Physics/Friction.md", "---\ntags: [physics]\n---\n# Friction\n\n## Idea 6\nThe angle between N and the total force is arctan of mu.\n\n"
                   "## Wedge\nA block on a wedge slides when the slope is steeper than the friction angle. See [[Ladder]].\n")
        self.write("03_Knowledge/Physics/Ladder.md", "# Ladder\n\nPut the pivot where most unknown forces meet. Also [[Friction#Idea 6|idea 6]].\n")
        self.write("02_Areas/Life.md", "# Life\n\n## Later\n- learn to cook soup\n\n## Rules\n- sleep at 22:00\n")
        self.write("02_Areas/Memory/Physics cards.md", "---\ntags: [memory]\n---\n# Physics cards\n\n### Why is the pivot at the wall a bad choice here?\nkind:: hard\nfrom:: [[Ladder]]\n\n^m-aaaaaa\n")
        self.write(f"00_Inbox/{TODAY}.md", f"---\ntags: [inbox]\n---\n# Inbox {TODAY}\n\n- [ ] 10:00 buy black tape\n- [ ] 11:00 read about the summer school\n- [x] 12:00 old thing\n")
        self.write("06_Private/diary.md", "secret flamingo\n")
        self.write("Home.md", "generated\n")
        (self.vault / "01_Daily").mkdir()
        (self.vault / "05_Reviews").mkdir()
        self.hub = self.root / "Plans"
        self.hub.mkdir()
        deadline = TODAY + timedelta(days=2)
        (self.hub / "Timeline.md").write_text(
            f"# Plan\n\n## 1. Master Deadline List\n| Date | Days | Milestone | Tier |\n|---|---|---|---|\n| {deadline:%b} {deadline.day}, {deadline.year} | 2 | Send the space camp form | A |\n", encoding="utf-8")
        self.conf, self.state = self.root / "tui.json", self.root / "state.json"      # state: only the dashboard has one
        self.conf.write_text(json.dumps({"schedule": [{"start": "08:00", "end": "11:00", "label": "Main", "source": "main"}, {"start": "13:00", "end": "14:00", "label": "Lunch", "source": ""},
                                                      {"start": "22:00", "end": "06:00", "label": "Sleep", "source": ""}],
                                         "shortcuts": [{"key": "n", "label": "Nandgame", "cmd": "xdg-open x"}]}), encoding="utf-8")
        self.cfg = {"paths": {k: self.root / k for k in ("holiday_roadmap", "maker_dashboard", "main_plan", "physics_plan")},
                    "home": {"countdown_items": 10, "brief_horizon_days": 14}}
        self.cfg["paths"].update(vault=self.vault, timeline=self.hub / "Timeline.md")
        for target, name, value in [
                (qwen, "PRIVATE", [self.vault / "06_Private"]), (qwen, "STATE", self.root / "cache"), (night, "QUEUE", self.vault / "99_System" / "Night queue.md"),
                (night, "STATE", self.root / "cache" / "night.json"), (recall, "CHATS", self.root / "chats"), (aglow, "load_config", lambda: self.cfg),
                (embed, "load", lambda path=None: {"files": {}}), (embed, "available", lambda: False), (memory, "UNITS", self.root / "units"), (night, "CFG", self.cfg)]:
            p = mock.patch.object(target, name, value)
            p.start()
            case.addCleanup(p.stop)
        self.ctx = control.FileCtx(self.cfg, self.conf)
        self.brain = recall.Brain([self.vault, self.hub], ["_ARCHIVE"], max_age=0)
        self.journal = control.Journal(self.root / "journal")

    def write(self, name, text):
        p = self.vault / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def read(self, name):
        return (self.vault / name).read_text(encoding="utf-8")

    def control(self, said=""):
        return control.Control(self.ctx, self.brain, self.journal, said=lambda: said)
