#!/usr/bin/env python3
"""Aglow command centre: builds Home.md and daily notes from the hubs, and captures notes.

Reads the plan files named in the settings (place.py) (never writes to them).
Writes only inside the Aglow vault.

    aglow.py home                 regenerate vault/Home.md
    aglow.py daily                create/refresh today's daily note
    aglow.py today                print today's brief (for /morning)
    aglow.py capture "text"       add a note to today's inbox file
    aglow.py <cmd> --date 2026-12-28   pretend it is another day (testing)
"""

import argparse
import importlib
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import place  # noqa: E402

ROOT = Path(__file__).resolve().parent
MONTHS = {m: i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1)}
DASH = r"[–—-]"


# ---------- helpers ----------

def load_config():
    cfg = place.settings()
    cfg["paths"] = {k: place.expand(v) for k, v in cfg["paths"].items()}
    return cfg


def tui_file():
    """Dashboard layout, schedule and shortcuts."""
    return Path(os.environ.get("AGLOW_TUI_CONFIG") or place.CONFIG / "tui.json")


def read(path):
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def write_safe(path, text):
    """Replace a whole file at once, so a crash leaves the old text or the new one, never half of it.
    Every call has its own temp file (hidden, so Obsidian ignores it): two programs can't mix their text."""
    path = Path(path).resolve()                    # a link stays a link
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    if mode is not None and not os.access(path, os.W_OK):
        raise PermissionError(f"{path} is read-only")
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "x", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())                   # on the disk before it takes the old file's place
        if mode is not None:
            tmp.chmod(mode)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def table_rows(lines):
    """Yield the cells of markdown table rows, skipping header separators."""
    for line in lines:
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        yield cells


def section(text, heading_regex):
    """Lines from a heading matching heading_regex up to the next heading of the same level."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+)\s", line)
        if m and re.search(heading_regex, line):
            level = len(m.group(1))
            out = []
            for nxt in lines[i + 1:]:
                h = re.match(r"^(#+)\s", nxt)
                if h and len(h.group(1)) <= level:
                    break
                out.append(nxt)
            return out
    return []


def plain(s):
    """Strip markdown emphasis and links for compact display."""
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    return s.replace("\\|", "|").strip()


def shorten(s, n):
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def infer_year(month, day, today):
    """Pick the year that puts month/day closest to today (plans span Dec→Jan)."""
    best = None
    for y in range(today.year - 1, today.year + 4):  # +4 so Feb 29 always finds a leap year
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best


def parse_day_range(text, today, year=None):
    """'Dec 26–27' / 'Jan 11–15' / 'Wed Dec 23' / 'Dec 7–12, 2026' -> (start, end) dates."""
    t = plain(text)
    m = re.search(rf"([A-Z][a-z]{{2}})[a-z]*\.?\s+(\d{{1,2}})(?!\d)"
                  rf"(?:\s*{DASH}\s*(?:([A-Z][a-z]{{2}})[a-z]*\.?\s+)?(\d{{1,2}})(?!\d))?"
                  rf"(?:,?\s*(\d{{4}}))?", t)
    if not m or m.group(1) not in MONTHS:
        return None
    mon1, d1 = MONTHS[m.group(1)], int(m.group(2))
    mon2 = MONTHS.get(m.group(3), mon1) if m.group(3) else mon1
    d2 = int(m.group(4)) if m.group(4) else d1
    y = int(m.group(5)) if m.group(5) else year
    try:
        start = date(y, mon1, d1) if y else infer_year(mon1, d1, today)
        if start is None:  # impossible date such as "Feb 30"
            return None
        end = date(start.year + (mon2 < mon1), mon2, d2)
    except (ValueError, TypeError):
        return None
    return start, end


# ---------- hub readers ----------

@dataclass
class Deadline:
    start: date
    end: date
    approx: bool
    milestone: str
    tier: str

    @property
    def star(self):
        return "⭐" in self.milestone


def read_deadlines(cfg, today):
    text = read(cfg["paths"]["timeline"])
    if not text:
        return [], "timeline not found"
    out = []
    for cells in table_rows(section(text, r"Master Deadline List")):
        if len(cells) < 3 or cells[0].lower().startswith("date"):
            continue
        rng = parse_day_range(cells[0], today)
        if not rng:
            continue  # e.g. "Early Feb 2027", "≈ Apr 2027": no day to count to
        out.append(Deadline(rng[0], rng[1], "≈" in cells[0], plain(cells[2]),
                            plain(cells[3]) if len(cells) > 3 else ""))
    return sorted(out, key=lambda d: d.start), None


def read_main_today(cfg, today):
    text = read(cfg["paths"]["main_plan"])
    if not text:
        return None
    for cells in table_rows(section(text, r"Day-by-day schedule")):
        if len(cells) < 4:
            continue
        rng = parse_day_range(cells[0], today)
        if rng and rng[0] <= today <= rng[1]:
            return {"hours": cells[1], "do": plain(cells[2]), "check": plain(cells[3])}
    return None


def read_two_projects(lines, today):
    """A table with one column per project: Date | Robot (~1 h) | Website (~1 h). "-" = nothing that day."""
    head = next((l for l in lines if l.lstrip().startswith("| Date")), "")
    names = [re.sub(r"\s*\(.*", "", plain(c)) for c in head.strip().strip("|").split("|")]
    for cells in table_rows(lines):
        rng = parse_day_range(plain(cells[0]), today)
        if rng and rng[0] <= today <= rng[1]:
            jobs = [(n, plain(c)) for n, c in zip(names[1:], cells[1:]) if not re.match(r"[-–—](\s|$)", plain(c))]
            if jobs and all(re.match(r"(Rest|Off)\b", c) for _, c in jobs):
                return {"do": jobs[0][1], "links": ""}
            return {"do": " · ".join(f"{n}: {c}" for n, c in jobs), "links": ""} if jobs else None
    return None


def read_holiday_today(cfg, today):
    text = read(cfg["paths"]["holiday_roadmap"])
    if not text:
        return None
    if two := read_two_projects(section(text, r"Day by day:"), today):
        return two
    for cells in table_rows(section(text, r"Skills block, day by day")):
        if len(cells) < 2:
            continue
        rng = parse_day_range(cells[0], today)
        if rng and rng[0] <= today <= rng[1]:
            return {"do": plain(cells[1]),
                    "links": plain(cells[3]) if len(cells) > 3 else ""}
    return None


def read_physics_today(cfg, today):
    """Today's line from the physics roadmap's week cards.

    Week 1 begins on the note's `start:` date, so moving that date shifts the whole plan.
    """
    text = read(cfg["paths"]["physics_plan"]) if "physics_plan" in cfg["paths"] else None
    m = re.search(r"^start:\s*(\d{4}-\d{2}-\d{2})\s*$", text or "", re.M)
    if not m:
        return None
    days = (today - date.fromisoformat(m.group(1))).days
    if days < 0:
        return None
    week = days // 7 + 1
    head = re.search(rf"^#+ Week {week} · .+? · (.+)$", text, re.M)
    if not head:
        return None
    rows = {plain(c[0]): plain(c[1]) for c in table_rows(section(text, rf"^#+ Week {week} · "))
            if len(c) > 1}
    day = "Mon Tue Wed Thu Fri Sat Sun".split()[days % 7]
    do = " · ".join(f"{k[4:]}: {v}" if k != day else v
                    for k, v in rows.items() if k.split()[0] == day)
    return {"week": week, "topic": head.group(1).strip(), "do": do,
            "check": rows.get("Done when", "")} if do else None


def read_maker(cfg):
    text = read(cfg["paths"]["maker_dashboard"])
    if not text:
        return []
    rows, in_table = [], False
    for cells in table_rows(text.splitlines()):
        if cells and cells[0] == "Project":
            in_table = True
            continue
        if in_table and len(cells) >= 3 and cells[0]:
            rows.append({"project": plain(cells[0]), "stage": plain(cells[1]),
                         "next": plain(cells[2]),
                         "expected": plain(cells[4]) if len(cells) > 4 else ""})
    return rows


IB_NAMES = {"Mathematics Analysis and Approaches": "Maths AA", "Business Management": "Business",
            "Computer Science": "Comp Sci", "Theory of knowledge Core": "TOK", "Theory of knowledge": "TOK"}
IB_LATE_DAYS = 14       # later than this = dropped on purpose, only counted
IB_WAIT_DAYS = 60       # work without a mark is listed this long after its date
IB_MILESTONE_DAYS = 60  # IA/EE/CAS steps appear this long before their date


def ib_name(s):
    return IB_NAMES.get(s) or re.sub(r"\s+(?:G\d\s+)?[SH]L$", "", s)


def read_ib(cfg, today):
    """Marks, targets and tasks from the school plan file. None if there is no usable file.

    A task's `weight` is the weight of its whole category (all tests share "20% Test").
    A subject's `need` is the average wanted on everything still unmarked to end the year on `target`.
    """
    path = cfg["paths"].get("ib_plan")
    try:
        data = json.loads(read(path) or "") if path else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return None
    subjects = []
    for g in data.get("grades", []):
        goal = (g.get("next") or [{}])[-1]  # the last step is the highest grade in view
        subjects.append({"key": g["subject"], "subject": ib_name(g["subject"]), "percent": g.get("percent"),
                         "grade": g.get("grade"), "coverage": g.get("coverage"),
                         "target": goal.get("grade"), "need": goal.get("needed"),
                         "diploma": g.get("diploma", True)})
    need = {s["key"]: s["need"] for s in subjects}

    def item(subject, title, due, what, weight=None, aim=None, approx=False):
        return {"subject": ib_name(subject), "title": title, "due": due, "days": (due - today).days,
                "what": what, "weight": weight, "aim": aim, "approx": approx}

    coming, waiting, late = [], [], []
    for t in data.get("tasks", []):
        due = ib_day(t.get("due_at"))
        if due is None or not (t.get("open") or t.get("awaiting_grade")):
            continue
        counts = t.get("category") == "Summative" and not t.get("excused")
        row = item(t["subject"], t["title"], due, t.get("task_type") or "Task",
                   t.get("weight") if counts else None, need.get(t["subject"]) if counts else None)
        if row["days"] >= 0:
            coming.append(row)
        elif t.get("open"):
            late.append(row)
        elif counts and row["days"] >= -IB_WAIT_DAYS:
            waiting.append(row)
    for e in data.get("exams", []):
        due = ib_day(e.get("date"))
        if due and due >= today:
            coming.append(item(e["subject"], e["name"], due, "Exam", aim=need.get(e["subject"])))
    for m in data.get("milestones", []):
        due = ib_day(m.get("due"))
        if due and m.get("status") != "done" and 0 <= (due - today).days <= IB_MILESTONE_DAYS:
            coming.append(item(m["name"], m["step"], due, "Milestone", approx=not m.get("confirmed")))
    coming.sort(key=lambda r: r["days"])
    waiting.sort(key=lambda r: -(r["weight"] or 0))
    late.sort(key=lambda r: -r["days"])
    marked = [s["grade"] for s in subjects if s["diploma"] and s["grade"]]
    # The plan is rebuilt even when a sync fails, so only the task file knows when ManageBac was last read.
    synced = ib_synced(cfg)
    day = ib_day(synced)
    return {"synced": synced[:16].replace("T", " ") or "never", "stale": day is None or (today - day).days >= 2,
            "subjects": subjects, "total": sum(marked), "out_of": 7 * len(marked),
            "coming": coming, "waiting": waiting,
            "late": [r for r in late if r["days"] >= -IB_LATE_DAYS],
            "old": [r for r in late if r["days"] < -IB_LATE_DAYS]}


def ib_synced(cfg):
    path = cfg["paths"].get("ib_tasks")
    try:
        return json.loads(read(path) or "{}").get("generated_at") or "" if path else ""
    except (ValueError, AttributeError):
        return ""


def ib_sync_result(code, output, before, after):
    """What to tell him after a sync: (worked, message)."""
    if "already active" in output:
        return False, "another IB sync is already running, try again in a few minutes"
    if code == 2:
        return False, "ManageBac login expired. Log in again with your sync script"
    if code != 0 or after == before:
        return False, f"IB sync failed (exit {code}), old data kept. See the log of your sync script"
    return True, "IB data updated"


def ib_day(s):
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def ib_goal(s):
    """What to score in a subject from now on: '70% → 5', '86% keeps 7'."""
    if s["need"] is None:
        return "—"
    if s["need"] > 100:
        return f"{s['target']} is out of reach"
    keeps = s["grade"] and s["target"] <= s["grade"]
    return f"{s['need']:.0f}% keeps {s['target']}" if keeps else f"{s['need']:.0f}% → {s['target']}"


def ib_weight(r):
    """'20% Test'; 0% = practice or excused work that does not count."""
    if r["weight"] is None and r["what"] in ("Exam", "Milestone"):
        return r["what"]
    return f"{r['weight'] or 0:g}% {shorten(r['what'], 16)}"


def ib_aim(r):
    return "—" if r["aim"] is None else (f"{r['aim']:.0f}%" if r["aim"] <= 100 else ">100%")


def ib_next(ib):
    """One line: the next thing due, or the subject furthest from its target."""
    now = ib["late"] + [r for r in ib["coming"] if r["days"] <= IB_LATE_DAYS]
    if now:
        r = now[0]
        when = f"{-r['days']}d late" if r["days"] < 0 else ("today" if r["days"] == 0 else f"in {r['days']}d")
        return f"{when}: {r['subject']}: {r['title']} ({ib_weight(r)}, aim {ib_aim(r)})"
    gaps = [s for s in ib["subjects"] if s["need"] is not None and s["percent"] is not None]
    if not gaps:
        return "nothing due"
    s = max(gaps, key=lambda s: s["need"] - s["percent"])
    return f"nothing due · biggest gap: {s['subject']} {s['percent']:.0f}% now, {ib_goal(s)}"


def inbox_count(cfg):
    inbox = cfg["paths"]["vault"] / "00_Inbox"
    n = 0
    for f in inbox.glob("*.md"):
        n += sum(1 for line in f.read_text(encoding="utf-8").splitlines()
                 if line.startswith("- [ ]"))
    return n


def append_log(cfg, today, text):
    """Add one line to the Log section of today's daily note (creating the note if needed)."""
    path = write_daily(cfg, today)
    note = path.read_text(encoding="utf-8")
    head, sep, rest = note.partition("## Log\n")
    if not sep:
        write_safe(path, note.rstrip() + f"\n\n## Log\n- {text}\n")
        return
    body, sep2, tail = rest.partition("\n## ")
    lines = [l for l in body.splitlines() if l.strip() not in ("-", "")]
    lines.append(f"- {text}")
    write_safe(path, head + sep + "\n".join(lines) + "\n" + (sep2 + tail if sep2 else ""))


# ---------- rendering ----------

def days_label(d, today):
    n = (d.start - today).days
    if d.start <= today <= d.end:
        return "now"
    return "today" if n == 0 else f"{n}d"


def render_today(cfg, today):
    main = read_main_today(cfg, today)
    skills = read_holiday_today(cfg, today)
    resting = [x for x in (main and main["do"], skills and skills["do"]) if x]
    if resting and all(re.match(r"(Rest|Off)\b", x) for x in resting):
        return ["- **Rest day — fully off.** 🎉"]
    lines = []
    if main:
        lines.append(f"- **Main plan ({main['hours']} h):** {main['do']}  \n"
                     f"  ✅ Done when: {main['check']}")
    if skills:
        extra = f" _(→ {skills['links']})_" if skills["links"] not in ("", "—") else ""
        lines.append(f"- **Skills:** {skills['do']}{extra}")
    physics = read_physics_today(cfg, today)
    if physics:
        lines.append(f"- **Study, week {physics['week']}, {physics['topic']}:** "
                     f"{physics['do']}  \n  ✅ Week done when: {physics['check']}")
    if not (main or skills):
        lines.append("- _No plan row for today._")
    return lines


def render_ib(ib, limit=6):
    if ib is None:
        return ["_IB data not found._"]
    lines = [f"**Estimated {ib['total']}/{ib['out_of']}** from the marks so far (not an official prediction)", "",
             "| Subject | Now | Grade | Year marked | Score from now on |", "|---|---:|:-:|---:|---|"]
    for s in ib["subjects"]:
        now = "—" if s["percent"] is None else f"{s['percent']:.0f}%"
        marked = "—" if s["coverage"] is None else f"{s['coverage']:.0f}%"
        lines.append(f"| {s['subject']} | {now} | {s['grade'] or '?'} | {marked} | {ib_goal(s)} |")

    def bullets(title, rows):
        if rows:
            lines.extend(["", f"**{title}**", ""])
        for r in rows[:limit]:
            lines.append(f"- {r['due'].strftime('%b %d')}{' (suggested)' if r['approx'] else ''} · "
                         f"{r['subject']}: {r['title']} — {ib_weight(r)}, aim {ib_aim(r)}")
        if len(rows) > limit:
            lines.append(f"- …and {len(rows) - limit} more")

    bullets("⚠ Late", ib["late"])
    bullets("Coming", ib["coming"])
    bullets("Waiting for a mark", ib["waiting"])
    if not (ib["late"] or ib["coming"]):
        lines += ["", "Nothing due. ✨"]
    lines.append(f"\n_IB data synced {ib['synced']}{' — old, sync again' if ib['stale'] else ''}_")
    return lines


def build_home(cfg, today):
    deadlines, err = read_deadlines(cfg, today)
    upcoming = [d for d in deadlines if d.end >= today][: cfg["home"]["countdown_items"]]
    goal = cfg["home"].get("goal", "")
    main = next((d for d in deadlines if goal and goal in d.milestone), None)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    out = ["---", "tags: [home]", f"updated: {now}", "---",
           "> [!info] Auto-generated by `aglow home` — don't edit, it gets overwritten.",
           ""]
    if main:
        out.append(f"# ⭐ {goal} in {(main.start - today).days} days")
        out.append("")

    out += ["## ⏳ Countdown", "", "| In | Date | Milestone |", "|---:|---|---|"]
    if err:
        out.append(f"| — | — | {err} |")
    for d in upcoming:
        when = d.start.strftime("%b %d")
        if d.end != d.start:
            when += "–" + d.end.strftime("%d" if d.end.month == d.start.month else "%b %d")
        when = ("≈ " if d.approx else "") + when
        ms = shorten(d.milestone, 110).replace("|", "\\|")
        out.append(f"| {'**' if d.star else ''}{days_label(d, today)}{'**' if d.star else ''} | {when} | {ms} |")

    out += ["", f"## 🎯 Today — {today.strftime('%a %b %d')}", ""] + render_today(cfg, today)

    out += ["", "## 🛠 Maker", "", "| Project | Stage | Next action |", "|---|---|---|"]
    for r in read_maker(cfg):
        out.append(f"| {r['project']} | {r['stage']} | {shorten(r['next'], 90).replace('|', chr(92) + '|')} |")

    out += ["", "## 📚 IB", ""] + render_ib(read_ib(cfg, today))

    n = inbox_count(cfg)
    out += ["", "## 📥 Inbox", "",
            f"{n} item{'s' if n != 1 else ''} waiting in [[00_Inbox]]" if n else "Inbox empty."]

    out += ["", "## 🔗 Hubs", "",
            " · ".join(f"[{k.replace('_', ' ')}]({p.as_uri()})" for k, p in cfg["paths"].items()
                       if k != "vault" and p.exists()), ""]
    return "\n".join(out)


def lines_from(module, cfg, what, day):
    """Lines from memory.py or work.py (their brief or week). A broken file there must not cost him the daily note."""
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        out = getattr(importlib.import_module(module), what)(cfg, day)
    except Exception as e:
        out = f"- **{module.capitalize()}:** could not be read ({type(e).__name__}), see `aglow doctor`"
    return out if isinstance(out, list) else [out] if out else []


def memory_line(cfg, what, day):
    return lines_from("memory", cfg, what, day)


def build_brief(cfg, today):
    deadlines, _ = read_deadlines(cfg, today)
    horizon = cfg["home"]["brief_horizon_days"]
    soon = [d for d in deadlines if d.end >= today and (d.start - today).days <= horizon]
    ib = read_ib(cfg, today)
    out = render_today(cfg, today)
    if soon:
        out.append(f"- **Next {horizon} days:** " + " · ".join(
            f"{shorten(d.milestone, 60)} ({days_label(d, today)})" for d in soon))
    if ib and (ib["late"] or any(r["days"] <= horizon for r in ib["coming"])):
        out.append(f"- **IB:** {ib_next(ib)}")
    return out + lines_from("work", cfg, "brief", today) + memory_line(cfg, "brief", today)


DAILY_TEMPLATE = """---
date: {iso}
tags: [daily]
---
## Brief
<!-- aglow:brief:start -->
<!-- aglow:brief:end -->

## Focus
<!-- claude:focus:start -->
<!-- claude:focus:end -->

## Log
-

## Reflection
- Went well:
- Change tomorrow:
"""


def replace_block(text, name, body):
    pat = re.compile(rf"(<!-- {name}:start -->\n).*?(<!-- {name}:end -->)", re.S)
    return pat.sub(lambda m: m.group(1) + body + "\n" + m.group(2), text, count=1)


def write_daily(cfg, today):
    path = cfg["paths"]["vault"] / "01_Daily" / f"{today.isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = read(path) or DAILY_TEMPLATE.format(iso=today.isoformat())
    text = replace_block(text, "aglow:brief", "\n".join(build_brief(cfg, today)))
    write_safe(path, text)
    return path


def capture(cfg, text, today):
    path = cfg["paths"]["vault"] / "00_Inbox" / f"{today.isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(f"---\ntags: [inbox]\n---\n# Inbox {today.isoformat()}\n\n", encoding="utf-8")
    stamp = datetime.now().strftime("%H:%M")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"- [ ] {stamp} {text.strip()}\n")
    return path


# ---------- focus + weekly review ----------

def read_focus(cfg, today):
    """Lines Claude wrote between the claude:focus markers in today's daily note."""
    text = read(cfg["paths"]["vault"] / "01_Daily" / f"{today.isoformat()}.md") or ""
    m = re.search(r"<!-- claude:focus:start -->\n(.*?)<!-- claude:focus:end -->", text, re.S)
    return [l.strip() for l in m.group(1).splitlines() if l.strip()] if m else []


def log_lines(text):
    """The non-empty bullet lines of a daily note's '## Log' section."""
    body = text.split("## Log", 1)[1] if "## Log" in text else ""
    body = re.split(r"\n## ", body, maxsplit=1)[0]
    return [l[2:].strip() for l in body.splitlines()[1:] if l.startswith("- ") and l[2:].strip()]


def day_schedule(conf, day=None):
    """The live block list for a day: conf["days"][date] if set, else the everyday template."""
    return conf.get("days", {}).get((day or date.today()).isoformat()) or conf["schedule"]


def block_hours(conf, day):
    """Hours per block label on that day."""
    out = {}
    for b in day_schedule(conf, day):
        try:
            h1, m1 = map(int, b["start"].split(":")); h2, m2 = map(int, b["end"].split(":"))
        except (KeyError, ValueError):
            continue
        out[b["label"]] = ((h2 * 60 + m2 - h1 * 60 - m1) % (24 * 60)) / 60
    return out


def week_stats(cfg, monday, conf=None):
    """Per-day numbers for the ISO week starting on monday, from the notes. (The measured hours are in work.py.)"""
    vault = cfg["paths"]["vault"]
    if conf is None:
        conf = json.loads(read(tui_file()) or '{"schedule": []}')
    days = []
    for i in range(7):
        d = monday + timedelta(days=i)
        note = read(vault / "01_Daily" / f"{d.isoformat()}.md")
        inbox = read(vault / "00_Inbox" / f"{d.isoformat()}.md") or ""
        lines = log_lines(note) if note else []
        by_hand = log_lines(replace_block(note, "aglow:log", "")) if note else []      # without the block of work.py
        ticked = [re.sub(r"^\[x\]\s*(\d{1,2}:\d{2}\s*)?", "", l).split(":", 1)[0].strip()
                  for l in by_hand if l.startswith("[x]")]
        ticked = list(dict.fromkeys(ticked))                                           # ticked twice is still one block
        hours = block_hours(conf, d)
        refl = note.split("## Reflection", 1)[1] if note and "## Reflection" in note else ""
        days.append({"date": d, "note": note is not None, "blocks": ticked,
                     "main_h": sum(hours.get(b, 0) for b in ticked if "main" in b.lower()),
                     "logs": len(lines), "captures": sum(1 for l in inbox.splitlines() if l.startswith("- [")),
                     "reflected": bool(re.search(r":[ \t]*[^\s]", refl))})
    return days


def render_week(cfg, monday):
    out = lines_from("work", cfg, "week", monday)
    ib = read_ib(cfg, date.today())
    if ib:
        out.append(f"- **IB now:** est. {ib['total']}/{ib['out_of']} · {ib_next(ib)}")
    out += memory_line(cfg, "week", monday)
    deadlines, _ = read_deadlines(cfg, monday + timedelta(days=7))
    nxt = [d for d in deadlines if 0 <= (d.start - monday).days - 7 <= 14]
    if nxt:
        out.append("- **Next 14 days after this week:** " + " · ".join(
            f"{d.start:%b %d} {shorten(d.milestone, 50)}" for d in nxt))
    return out


WEEK_TEMPLATE = """---
week: {week}
tags: [review]
---
# Weekly review {week}

## Numbers (generated)
<!-- aglow:week:start -->
<!-- aglow:week:end -->

## What moved forward
-

## What got stuck, and why
-

## Plan check
- Next 14 days of deadlines still realistic?
- One thing to drop (one in, one out):

## Next week: 1–3 goals
-
"""


def write_week(cfg, today):
    """Create or refresh vault/05_Reviews/YYYY-Www.md (only the generated block is rewritten)."""
    monday = today - timedelta(days=today.weekday())
    iso = monday.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    path = cfg["paths"]["vault"] / "05_Reviews" / f"{week}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = read(path) or WEEK_TEMPLATE.format(week=week)
    write_safe(path, replace_block(text, "aglow:week", "\n".join(render_week(cfg, monday))))
    return path


# ---------- CLI ----------

def main(argv=None):
    p = argparse.ArgumentParser(prog="aglow", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["home", "daily", "today", "capture", "week", "focus"])
    p.add_argument("text", nargs="*", help="text for capture")
    p.add_argument("--date", help="YYYY-MM-DD, default today")
    a = p.parse_args(argv)
    cfg = load_config()
    today = date.fromisoformat(a.date) if a.date else date.today()

    if a.cmd == "capture":
        text = " ".join(a.text) or sys.stdin.read()
        if not text.strip():
            p.error("nothing to capture")
        print(f"captured → {capture(cfg, text, today)}")
    elif a.cmd == "home":
        home = cfg["paths"]["vault"] / "Home.md"
        write_safe(home, build_home(cfg, today))
        print(f"updated → {home}")
    elif a.cmd == "daily":
        print(f"daily → {write_daily(cfg, today)}")
    elif a.cmd == "today":
        print("\n".join(build_brief(cfg, today)))
    elif a.cmd == "week":
        print(f"week → {write_week(cfg, today)}")
    elif a.cmd == "focus":
        print("\n".join(read_focus(cfg, today)) or "(no focus set — run /morning in Claude)")


if __name__ == "__main__":
    main()
