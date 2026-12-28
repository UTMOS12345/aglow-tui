"""School data of the IB Diploma: marks, targets and coming work, read from two JSON files.

plan   {"grades": [{subject, percent, grade, coverage, next: [{grade, needed}], diploma}], "tasks": [{subject, title, due_at, open,
       awaiting_grade, category, task_type, weight, excused}], "exams": [{subject, name, date}], "milestones": [{name, step, due, status}]}
tasks  {"generated_at": "2027-01-20T08:00"}: when the school's site was last read

Any script may write them. No screen code here (that is panel.py).
"""

import json
import os
import re
import subprocess
import threading
import time
from datetime import date

import aglow
import machine

LIMIT = 420             # seconds to wait for the sync script
NAMES = {"Mathematics Analysis and Approaches": "Maths AA", "Business Management": "Business",
            "Computer Science": "Comp Sci", "Theory of knowledge Core": "TOK", "Theory of knowledge": "TOK"}
LATE_DAYS = 14       # later than this = dropped on purpose, only counted
WAIT_DAYS = 60       # work without a mark is listed this long after its date
MILESTONE_DAYS = 60  # IA/EE/CAS steps appear this long before their date


def short_name(s):
    return NAMES.get(s) or re.sub(r"\s+(?:G\d\s+)?[SH]L$", "", s)


def read(plan, tasks, today):
    """Marks, targets and tasks from the school plan file. None if there is no usable file.

    A task's `weight` is the weight of its whole category (all tests share "20% Test").
    A subject's `need` is the average wanted on everything still unmarked to end the year on `target`.
    """
    try:
        data = json.loads(aglow.read(plan) or "") if plan else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return None
    subjects = []
    for g in data.get("grades", []):
        goal = (g.get("next") or [{}])[-1]  # the last step is the highest grade in view
        subjects.append({"key": g["subject"], "subject": short_name(g["subject"]), "percent": g.get("percent"),
                         "grade": g.get("grade"), "coverage": g.get("coverage"),
                         "target": goal.get("grade"), "need": goal.get("needed"),
                         "diploma": g.get("diploma", True)})
    need = {s["key"]: s["need"] for s in subjects}

    def item(subject, title, due, what, worth=None, target=None, approx=False):
        return {"subject": short_name(subject), "title": title, "due": due, "days": (due - today).days,
                "what": what, "weight": worth, "aim": target, "approx": approx}

    coming, waiting, late = [], [], []
    for t in data.get("tasks", []):
        due = day_of(t.get("due_at"))
        if due is None or not (t.get("open") or t.get("awaiting_grade")):
            continue
        counts = t.get("category") == "Summative" and not t.get("excused")
        row = item(t["subject"], t["title"], due, t.get("task_type") or "Task",
                   t.get("weight") if counts else None, need.get(t["subject"]) if counts else None)
        if row["days"] >= 0:
            coming.append(row)
        elif t.get("open"):
            late.append(row)
        elif counts and row["days"] >= -WAIT_DAYS:
            waiting.append(row)
    for e in data.get("exams", []):
        due = day_of(e.get("date"))
        if due and due >= today:
            coming.append(item(e["subject"], e["name"], due, "Exam", target=need.get(e["subject"])))
    for m in data.get("milestones", []):
        due = day_of(m.get("due"))
        if due and m.get("status") != "done" and 0 <= (due - today).days <= MILESTONE_DAYS:
            coming.append(item(m["name"], m["step"], due, "Milestone", approx=not m.get("confirmed")))
    coming.sort(key=lambda r: r["days"])
    waiting.sort(key=lambda r: -(r["weight"] or 0))
    late.sort(key=lambda r: -r["days"])
    marked = [s["grade"] for s in subjects if s["diploma"] and s["grade"]]
    # The plan is rebuilt even when a sync fails, so only the task file knows when ManageBac was last read.
    at = synced(tasks)
    day = day_of(at)
    return {"synced": at[:16].replace("T", " ") or "never", "stale": day is None or (today - day).days >= 2,
            "subjects": subjects, "total": sum(marked), "out_of": 7 * len(marked),
            "coming": coming, "waiting": waiting,
            "late": [r for r in late if r["days"] >= -LATE_DAYS],
            "old": [r for r in late if r["days"] < -LATE_DAYS]}


def synced(tasks):
    try:
        return json.loads(aglow.read(tasks) or "{}").get("generated_at") or "" if tasks else ""
    except (ValueError, AttributeError):
        return ""


def sync_result(code, output, before, after):
    """What to tell him after a sync: (worked, message)."""
    if "already active" in output:
        return False, "another IB sync is already running, try again in a few minutes"
    if code == 2:
        return False, "ManageBac login expired. Log in again with your sync script"
    if code != 0 or after == before:
        return False, f"IB sync failed (exit {code}), old data kept. See the log of your sync script"
    return True, "IB data updated"


def day_of(s):
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def goal_text(s):
    """What to score in a subject from now on: '70% → 5', '86% keeps 7'."""
    if s["need"] is None:
        return "—"
    if s["need"] > 100:
        return f"{s['target']} is out of reach"
    keeps = s["grade"] and s["target"] <= s["grade"]
    return f"{s['need']:.0f}% keeps {s['target']}" if keeps else f"{s['need']:.0f}% → {s['target']}"


def weight(r):
    """'20% Test'; 0% = practice or excused work that does not count."""
    if r["weight"] is None and r["what"] in ("Exam", "Milestone"):
        return r["what"]
    return f"{r['weight'] or 0:g}% {aglow.shorten(r['what'], 16)}"


def aim(r):
    return "—" if r["aim"] is None else (f"{r['aim']:.0f}%" if r["aim"] <= 100 else ">100%")


def next_line(ib):
    """One line: the next thing due, or the subject furthest from its target."""
    now = ib["late"] + [r for r in ib["coming"] if r["days"] <= LATE_DAYS]
    if now:
        r = now[0]
        when = f"{-r['days']}d late" if r["days"] < 0 else ("today" if r["days"] == 0 else f"in {r['days']}d")
        return f"{when}: {r['subject']}: {r['title']} ({weight(r)}, aim {aim(r)})"
    gaps = [s for s in ib["subjects"] if s["need"] is not None and s["percent"] is not None]
    if not gaps:
        return "nothing due"
    s = max(gaps, key=lambda s: s["need"] - s["percent"])
    return f"nothing due · biggest gap: {s['subject']} {s['percent']:.0f}% now, {goal_text(s)}"


def render(ib, limit=6):
    if ib is None:
        return ["_IB data not found._"]
    lines = [f"**Estimated {ib['total']}/{ib['out_of']}** from the marks so far (not an official prediction)", "",
             "| Subject | Now | Grade | Year marked | Score from now on |", "|---|---:|:-:|---:|---|"]
    for s in ib["subjects"]:
        now = "—" if s["percent"] is None else f"{s['percent']:.0f}%"
        marked = "—" if s["coverage"] is None else f"{s['coverage']:.0f}%"
        lines.append(f"| {s['subject']} | {now} | {s['grade'] or '?'} | {marked} | {goal_text(s)} |")

    def bullets(title, rows):
        if rows:
            lines.extend(["", f"**{title}**", ""])
        for r in rows[:limit]:
            lines.append(f"- {r['due'].strftime('%b %d')}{' (suggested)' if r['approx'] else ''} · "
                         f"{r['subject']}: {r['title']} — {weight(r)}, aim {aim(r)}")
        if len(rows) > limit:
            lines.append(f"- …and {len(rows) - limit} more")

    bullets("⚠ Late", ib["late"])
    bullets("Coming", ib["coming"])
    bullets("Waiting for a mark", ib["waiting"])
    if not (ib["late"] or ib["coming"]):
        lines += ["", "Nothing due. ✨"]
    lines.append(f"\n_IB data synced {ib['synced']}{' — old, sync again' if ib['stale'] else ''}_")
    return lines


def news(old, new):
    """What a sync changed: marks that moved, tasks that came or got a mark."""
    if not (old and new):
        return ""
    was, out = {s["key"]: s for s in old["subjects"]}, []
    for s in new["subjects"]:
        b = was.get(s["key"])
        if b and s["percent"] is not None and (b["percent"] is None or round(s["percent"], 1) != round(b["percent"], 1)):
            out.append(f"{s['subject']}: {'—' if b['percent'] is None else format(b['percent'], '.1f') + '%'} → {s['percent']:.1f}% (grade {s['grade'] or '?'})")
    known = {(r["subject"], r["title"]) for r in old["coming"] + old["late"]}
    out += [f"new task: {r['subject']}: {r['title']} ({r['due']:%b %d})" for r in new["coming"] if (r["subject"], r["title"]) not in known and r["what"] != "Milestone"]
    waited = {(r["subject"], r["title"]) for r in old["waiting"]} - {(r["subject"], r["title"]) for r in new["waiting"]}
    out += [f"marked now: {s}: {t}" for s, t in sorted(waited)]
    return "New: " + "; ".join(out) if out else "Nothing changed since the last time."


class School:
    """The files and the sync script of this user."""

    def __init__(self, plan, tasks, script, state):
        self.plan, self.tasks, self.script, self.log = plan, tasks, script, state / "sync.log"
        self.running = threading.Lock()

    def read(self, today=None):
        return read(self.plan, self.tasks, today or date.today())

    def sync(self, cancelled=lambda: False):
        """Run the user's own sync script and wait for it: (worked, what is new). It writes to a log file and goes on when Aglow is closed."""
        if not self.script or not self.script.exists():
            return False, "there is no sync script (sync under [plugin.ib] in your settings)"
        if not self.running.acquire(blocking=False):
            return False, "the update is already running"
        try:
            before, old = synced(self.tasks), self.read()
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log, "w", encoding="utf-8") as out:
                proc = subprocess.Popen(machine.script(self.script), stdin=subprocess.DEVNULL, stdout=out, stderr=out, **machine.APART,
                                        env={**os.environ, "MB_RETRY_DELAYS": ""})
            end = time.time() + LIMIT
            while proc.poll() is None:
                if cancelled() or time.time() > end:
                    return False, "the school site is still being read in the background; look again in a few minutes"
                time.sleep(0.2)
            ok, said = sync_result(proc.returncode, self.log.read_text(errors="replace", encoding="utf-8"), before, synced(self.tasks))
            return ok, f"{said}\n{news(old, self.read())}".strip() if ok else said
        except OSError as e:
            return False, f"the sync could not start: {e}"
        finally:
            self.running.release()
